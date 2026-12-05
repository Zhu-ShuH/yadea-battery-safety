"""Frozen quality cohorts and engineering review records. No online truth labels."""

import hashlib
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

from . import engine
from .store import StoreError, encode, new_id, now


SCHEMA = """
CREATE TABLE IF NOT EXISTS quality_pack_metadata (
    replay_id TEXT NOT NULL, battery_id TEXT NOT NULL, field TEXT NOT NULL,
    value TEXT NOT NULL, source TEXT NOT NULL, verified INTEGER NOT NULL, reviewer TEXT NOT NULL,
    PRIMARY KEY(replay_id,battery_id,field),
    FOREIGN KEY(replay_id,battery_id) REFERENCES packs(replay_id,battery_id)
);
CREATE TABLE IF NOT EXISTS quality_investigations (
    id TEXT PRIMARY KEY, replay_id TEXT NOT NULL REFERENCES replays(id),
    snapshot TEXT NOT NULL, sha256 TEXT NOT NULL, request_id TEXT NOT NULL, request_body TEXT NOT NULL,
    UNIQUE(replay_id,request_id)
);
CREATE TABLE IF NOT EXISTS engineering_experiments (
    id TEXT PRIMARY KEY, improvement_id TEXT NOT NULL REFERENCES improvements(id),
    request_id TEXT NOT NULL, request_body TEXT NOT NULL, record TEXT NOT NULL, decision TEXT,
    UNIQUE(improvement_id,request_id)
);
"""
FIELDS = ("model", "batch", "firmware")
ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/data-simulation/p1-new-holdout.json"


def digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def metadata(store, replay):
    rows = store.db.execute("SELECT * FROM packs WHERE replay_id=? ORDER BY battery_id", (replay["id"],))
    generated = replay["source_kind"] == "simulation"
    by_pack = {row["battery_id"]: {
        field: {"value": row[field] if generated else None, "verified": generated,
                "source": "仿真回放配置" if generated else None, "reviewer": None}
        for field in FIELDS} for row in rows}
    for row in store.db.execute("SELECT * FROM quality_pack_metadata WHERE replay_id=?", (replay["id"],)):
        by_pack[row["battery_id"]][row["field"]] = {
            "value": row["value"], "source": row["source"], "verified": bool(row["verified"]), "reviewer": row["reviewer"]}
    return by_pack


def verify_metadata(store, replay_id, battery_id, fields, reviewer):
    with store.lock, store.db:
        replay = store._latest(replay_id)
        if replay["source_kind"] != "imported":
            raise StoreError(409, "仿真资料由回放配置生成。")
        store._one("SELECT 1 FROM packs WHERE replay_id=? AND battery_id=?", (replay_id, battery_id), "电池不在该回放中")
        if not fields or not set(fields) <= set(FIELDS):
            raise StoreError(422, "请选择型号、批次或固件字段。")
        for key, value in fields.items():
            store.db.execute("""INSERT INTO quality_pack_metadata VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(replay_id,battery_id,field) DO UPDATE SET value=excluded.value,
                source=excluded.source,verified=excluded.verified,reviewer=excluded.reviewer""",
                (replay_id, battery_id, key, value["value"], value["source"], value["verified"], reviewer))
            store.db.execute(f"UPDATE packs SET {key}=? WHERE replay_id=? AND battery_id=?",
                             (value["value"] if value["verified"] else "待核实", replay_id, battery_id))
        return metadata(store, replay)[battery_id]


def read_investigation(store, id_):
    row = store._one("SELECT snapshot,sha256 FROM quality_investigations WHERE id=?", (id_,), "调查记录不存在")
    return {**json.loads(row["snapshot"]), "sha256": row["sha256"]}


def observation_clock(store, replay):
    if replay["source_kind"] != "imported":
        return {}, replay["completed_windows"]
    rows = store.db.execute("""SELECT s.battery_id,s.payload,MAX(w.idx) AS last_window FROM samples s
        JOIN windows w ON w.replay_id=s.replay_id AND w.battery_id=s.battery_id
        WHERE s.replay_id=? AND s.seq=0 GROUP BY s.battery_id""",(replay["id"],))
    origins, ends = {}, []
    for row in rows:
        ts = json.loads(row["payload"]).get("ts")
        if ts:
            origin = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            origins[row["battery_id"]] = origin
            ends.append(origin + timedelta(seconds=(row["last_window"]+1) * engine.WINDOW_SECONDS))
    if not origins:
        return {}, 0
    windows = math.ceil((max(ends) - min(origins.values())).total_seconds() / engine.WINDOW_SECONDS)
    return origins, windows


def _cohort(store, replay_id, batch, pack_ids, start, end, origins, observed_at):
    observed, affected, confirmed, references, excluded = [], set(), set(), [], []
    valid_windows = {}
    for battery in pack_ids:
        first, stop = start, end
        if observed_at:
            origin = origins.get(battery)
            first, stop = (0, 0) if origin is None else (
                max(0, math.ceil((observed_at[0] - origin).total_seconds() / engine.WINDOW_SECONDS)),
                math.floor((observed_at[1] - origin).total_seconds() / engine.WINDOW_SECONDS))
        wins = [r[0] for r in store.db.execute("""SELECT idx FROM windows WHERE replay_id=? AND battery_id=?
            AND idx>=? AND idx<? AND mode='charge' AND valid=1 ORDER BY idx""", (replay_id, battery, first, stop))]
        valid_windows[battery] = wins
        if len(wins) < 5:
            excluded.append({"battery_id": battery, "reason": "fewer_than_five_valid_windows", "valid_windows": len(wins)})
            continue
        observed.append(battery)
        events = store.db.execute("""SELECT e.id AS event_id,e.trigger_window,t.id AS ticket_id,t.outcome,t.status
            FROM events e LEFT JOIN tickets t ON t.event_id=e.id WHERE e.replay_id=? AND e.battery_id=?
            AND e.severity='red' AND e.cause='charge_dual_signal' AND e.trigger_window>=?
            AND e.trigger_window<? ORDER BY e.trigger_window""", (replay_id, battery, first, stop))
        for row in events:
            affected.add(battery)
            references.append({"battery_id": battery, **dict(row)})
            if row["outcome"] == "confirmed" and row["status"] in ("reviewed", "closed"):
                confirmed.add(battery)
    return {"batch": batch, "registered": len(pack_ids), "observed": len(observed),
            "affected": len(affected), "confirmed": len(confirmed), "included_packs": observed,
            "affected_packs": sorted(affected), "confirmed_packs": sorted(confirmed), "excluded": excluded,
            "valid_window_indices": valid_windows, "references": references,
            "rate": len(affected) / len(observed) if observed else None}


def create_investigation(store, body, actor):
    with store.lock, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        replay = store._latest(body["replay_id"])
        run = replay["id"]
        previous = store.db.execute("SELECT * FROM quality_investigations WHERE replay_id=? AND request_id=?",
                                    (run, body["request_id"])).fetchone()
        if previous:
            if previous["request_body"] != encode(body):
                raise StoreError(409, "此请求号已用于另一调查。")
            return read_investigation(store, previous["id"])
        start, end = body["start_window"], body["end_window"]
        origins, max_end = observation_clock(store, replay)
        if not 0 <= start < end <= max_end or body["batch"] == body["baseline_batch"]:
            raise StoreError(422, "请选两个不同批次及已完成的观察窗口。")
        records = metadata(store, replay)
        unknown = {bid: [f for f in FIELDS if not values[f]["verified"]]
                   for bid, values in records.items() if not all(values[f]["verified"] for f in FIELDS)}
        groups, evidence, observed_at = [], {}, None
        if replay["source_kind"] == "imported":
            if not origins:
                raise StoreError(422, "导入观测时间缺失，无法冻结共同观察期。")
            clock = min(origins.values())
            observed_at = [clock + timedelta(seconds=idx * engine.WINDOW_SECONDS) for idx in (start, end)]
        for batch in (body["batch"], body["baseline_batch"]):
            ids = [bid for bid, fields in records.items() if bid not in unknown
                   and all(fields[key]["value"] == value for key, value in
                           (("model", body["model"]), ("firmware", body["firmware"]), ("batch", batch)))]
            if not ids:
                missing = sorted({f for values in unknown.values() for f in values})
                raise StoreError(422, f"批次 {batch} 缺少已核实的可比资料：" + "、".join(missing or FIELDS))
            groups.append(_cohort(store, run, batch, ids, start, end, origins, observed_at))
            evidence.update({bid: records[bid] for bid in ids})
        relevant = set(evidence)
        feedback_ids = set()
        unlocated = 0
        for row in store.db.execute("SELECT id,battery_id,snapshot FROM owner_feedback"):
            if row["battery_id"] not in relevant:
                continue
            captured = json.loads(row["snapshot"])
            if captured.get("replay_id") != run:
                continue
            windows = (captured.get("charge_outlook") or {}).get("windows", [])
            end_seq = windows[-1].get("end_seq") if windows else None
            if type(end_seq) is not int:
                unlocated += 1
            elif start <= (end_seq - 1) // engine.WINDOW_SECONDS < end:
                feedback_ids.add(row["id"])
        shadow_count = sum(1 for row in store.db.execute("""SELECT battery_id FROM analysis_leads WHERE replay_id=?
            AND window_index>=? AND window_index<?""", (run, start, end)) if row["battery_id"] in relevant)
        pictures = 0
        if store.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='feedback_attachment_links'").fetchone():
            pictures = len({row["attachment_id"] for row in store.db.execute(
                "SELECT feedback_id,attachment_id FROM feedback_attachment_links") if row["feedback_id"] in feedback_ids})
        snapshot = {"id": new_id("QI"), "replay_id": run, "source_kind": replay["source_kind"],
                    "source_sha256": json.loads(replay.get("source_meta") or "{}").get("sha256"),
                    "scenario": replay["scenario"], "seed": replay["seed"], "rule_version": replay["rule_version"],
                    "created_at": now(), "created_by": actor, "model": body["model"], "firmware": body["firmware"],
                    "mode": "charge", "window_range": [start, end], "metadata": evidence,
                    "observation_times": [ts.isoformat() for ts in observed_at] if observed_at else None,
                    "unverified_fields": unknown, "groups": groups,
                    "difference": groups[0]["rate"] - groups[1]["rate"] if all(g["observed"] for g in groups) else None,
                    "supplementary": {"feedback": len(feedback_ids), "unlocated_feedback": unlocated,
                                      "attachments": pictures, "shadow_leads": shadow_count}}
        store.db.execute("INSERT INTO quality_investigations VALUES(?,?,?,?,?,?)",
                         (snapshot["id"], run, encode(snapshot), digest(snapshot), body["request_id"], encode(body)))
        return {**snapshot, "sha256": digest(snapshot)}


def holdout():
    try:
        return json.loads(REPORT.read_bytes())
    except (OSError, ValueError) as exc:
        raise StoreError(503, "离线留出报告未就绪，请先运行评估。") from exc


def experiment(store, id_):
    with store.lock:
        row = store._one("SELECT record,decision FROM engineering_experiments WHERE id=?", (id_,), "实验不存在")
        record = json.loads(row["record"])
        return {**record, "decision": json.loads(row["decision"]) if row["decision"] else None}


def run_experiment(store, improvement_id, body, actor):
    with store.lock, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        prev = store.db.execute("SELECT id,request_body FROM engineering_experiments WHERE improvement_id=? AND request_id=?",
                                (improvement_id, body["request_id"])).fetchone()
        if prev:
            if prev["request_body"] != encode(body):
                raise StoreError(409, "此请求号已用于其他实验。")
            return experiment(store, prev["id"])
        case = store._improvement(improvement_id)
        if not case["investigation_id"]:
            raise StoreError(409, "正式实验需从已冻结的质量调查建立改进单。")
        snapshot = read_investigation(store, case["investigation_id"])
        data = holdout()
        mid = body["candidate"]
        if mid not in data["models"] or mid == data["baseline"]:
            raise StoreError(422, "请选择已登记的对照候选。")
        current, candidate = data["models"][data["baseline"]], data["models"][mid]
        targets = {"min_paired": body["min_paired"], "min_lead_gain_seconds": body["min_lead_gain_seconds"],
                   "no_additional_false_events": True, "no_recall_loss": True}
        checks = {"false_alarm_load": candidate["false_events_per_1000h"] <= current["false_events_per_1000h"],
                  "event_recall": candidate["event_recall"] >= current["event_recall"],
                  "median_lead_gain": candidate["paired_median_gain_seconds"] is not None and
                      candidate["paired_median_gain_seconds"] >= targets["min_lead_gain_seconds"]}
        enough = candidate["paired_events"] >= targets["min_paired"] and candidate["valid_charge_hours"] > 0
        gate = "insufficient_evidence" if not enough else ("met" if all(checks.values()) else "not_met")
        record = {"id": new_id("EX"), "status": "completed", "gate": gate, "checks": checks, "targets": targets,
                  "created_by": actor, "created_at": now(), "improvement_id": improvement_id, "investigation": snapshot,
                  "hypothesis": case["hypothesis"], "planned_action": case["action"], "rule_version": snapshot["rule_version"],
                  "material_process_version": body.get("material_process_version") or None,
                  "authorized_source": body.get("authorized_source") or None,
                  "scope": "独立仿真留出；仅限内部评审", "data_sha256": data["data_sha256"],
                  "evaluated_rule": data["rule"],
                  "report_sha256": digest(data), "baseline_id": data["baseline"], "candidate_id": mid,
                  "baseline": current, "candidate": candidate,
                  "failures": data["failures"].get(mid, []), "regression": data["regression"],
                  "coverage": {"eligible": data["eligible"], "scored": data["scored"], "rejections": data["rejection_reasons"]},
                  "runs": [{k: r[k] for k in ("scenario", "seed", "input_sha256", "profile", "event_seq",
                            "first_rule_red_window", "incorrectly_scored", "scored_after_red")} |
                            {"models": {key:r["models"][key] for key in (mid, data["baseline"])}} for r in data["runs"]]}
        if record["material_process_version"] and not record["authorized_source"]:
            raise StoreError(422, "请填写待核对物料或工艺版本的授权资料来源。")
        store.db.execute("INSERT INTO engineering_experiments VALUES(?,?,?,?,?,NULL)",
                         (record["id"], improvement_id, body["request_id"], encode(body), encode(record)))
        return {**record, "decision": None}


def decide(store, id_, body, reviewer):
    with store.lock, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        record = experiment(store, id_)
        prev = record["decision"]
        if prev:
            if all(prev.get(key) == value for key, value in body.items()) and prev["reviewer"] == reviewer:
                return record
            raise StoreError(409, "此实验已有归档决定，请为新条件登记另一次实验。")
        if body["choice"] == "internal_review" and record["gate"] != "met":
            raise StoreError(409, "门槛未满足，可记录继续收证或放弃。")
        decision = {**body, "reviewer": reviewer, "at": now()}
        store.db.execute("UPDATE engineering_experiments SET decision=? WHERE id=?", (encode(decision), id_))
        return {**record, "decision": decision}


def markdown(record):
    groups = record["investigation"]["groups"]
    lines = [f"# 研发实验归档 {record['id']}", "", record["scope"], "",
             f"调查 {record['investigation']['id']}　快照 SHA256 {record['investigation']['sha256']}",
             f"改进单 {record['improvement_id']}　规则 {record['rule_version']}",
             f"样本清单 SHA256 {record['data_sha256']}　评估报告 SHA256 {record['report_sha256']}", "",
             "| 批次 | 登记 | 纳入 | 同类红警 | 人工确认 |", "|---|---:|---:|---:|---:|"]
    lines += [f"| {g['batch']} | {g['registered']} | {g['observed']} | {g['affected']} | {g['confirmed']} |" for g in groups]
    lines.extend(["", f"现行 {record['baseline_id']}，候选 {record['candidate_id']}。",
                  f"实验状态 {record['status']}。按预设目标判定为 {record['gate']}。",
                  f"保留失败案例 {len(record['failures'])} 条。", "", "## 完整冻结记录", "",
                  "```json", json.dumps(record, ensure_ascii=False, indent=2), "```", ""])
    return "\n".join(lines)
