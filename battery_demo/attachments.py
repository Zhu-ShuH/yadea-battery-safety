"""Owner image evidence, versioned confirmations and a recoverable local OCR queue."""

import hashlib
import importlib.util
import io
import json
import multiprocessing
import os
import re
import threading
import time
import unicodedata
import uuid
import warnings

from .label_ocr import read_document

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 24_000_000
DRAFT_DAYS = 7
FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS owner_attachments(
    id TEXT PRIMARY KEY, battery_id TEXT NOT NULL, owner_key TEXT NOT NULL, request_id TEXT NOT NULL,
    source_hash TEXT NOT NULL, mime TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
    image BLOB NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
    lines TEXT NOT NULL DEFAULT '[]', fields TEXT NOT NULL DEFAULT '[]', created REAL NOT NULL,
    lease_until REAL NOT NULL DEFAULT 0, UNIQUE(battery_id,owner_key,request_id)
);
CREATE TABLE IF NOT EXISTS attachment_confirmations(
    attachment_id TEXT NOT NULL REFERENCES owner_attachments(id) ON DELETE CASCADE,
    version INTEGER NOT NULL, request_id TEXT NOT NULL, request_body TEXT NOT NULL, fields TEXT NOT NULL,
    PRIMARY KEY(attachment_id,version), UNIQUE(attachment_id,request_id)
);
CREATE TABLE IF NOT EXISTS attachment_vision(
    attachment_id TEXT PRIMARY KEY REFERENCES owner_attachments(id) ON DELETE CASCADE,
    model TEXT NOT NULL, readings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attachment_retries(
    attachment_id TEXT NOT NULL REFERENCES owner_attachments(id) ON DELETE CASCADE, request_id TEXT NOT NULL,
    PRIMARY KEY(attachment_id,request_id)
);
CREATE TABLE IF NOT EXISTS feedback_attachment_links(
    feedback_id TEXT NOT NULL REFERENCES owner_feedback(id),
    attachment_id TEXT NOT NULL, version INTEGER NOT NULL, message_id INTEGER,
    PRIMARY KEY(feedback_id,attachment_id,version),
    FOREIGN KEY(attachment_id,version) REFERENCES attachment_confirmations(attachment_id,version)
);
"""
META = "id,battery_id,owner_key,source_hash,mime,status,detail,width,height,fields,lines"
READER_REVISION = 3
PREVIEW_NUMBER = r"[0-9]{1,5}(?:\.[0-9]{1,2})?"
PREVIEW_UNIT = r"km\s*/\s*h|kph|mph|km|mi|rpm|V|m?A|Ah|Wh|k?W|Hz|°\s*[CF]|%|伏|安时|瓦时|公里"
PREVIEW_LABEL = (r"speed|gear|range|ready|power|sport|eco|mode|trip|odo|rpm|abs|soc|battery|level|input|output|"
                 r"capacity|voltage|current|temperature|temp|车速|速度|挡位|档位|里程|续航|电量|电压|电流|容量|温度|输入|输出")
PREVIEW_READING = re.compile(rf"(?:{PREVIEW_NUMBER})(?:\s*(?:{PREVIEW_UNIT}))?|"
                             rf"(?:{PREVIEW_LABEL})(?:\s*[:：]?\s*{PREVIEW_NUMBER}(?:\s*(?:{PREVIEW_UNIT}))?)?|"
                             rf"(?:{PREVIEW_UNIT})|(?:[01]?[0-9]|2[0-3]):[0-5][0-9]", re.IGNORECASE)


def text_preview(lines):
    """Surface clearly legible fragments even when their positions or meanings are unresolved."""
    candidates = {}
    for line in lines:
        if not isinstance(line, dict) or line.get("weak_detail") or not isinstance(line.get("text"), str):
            continue
        box, confidence = line.get("box"), line.get("confidence")
        if not isinstance(box, (list, tuple)) or len(box) != 4 or not all(isinstance(n, (int, float)) for n in box):
            continue
        if not isinstance(confidence, (int, float)) or not 0.92 <= confidence <= 1:
            continue
        text = " ".join(unicodedata.normalize("NFKC", line["text"]).split())
        if not PREVIEW_READING.fullmatch(text):
            continue
        left, top, right, bottom = box
        if right <= left or bottom <= top:
            continue
        # Bounding boxes can span a vertical row of scale ticks merged by OCR.
        # Estimate glyph size in both directions before ranking prominent print.
        size = min(bottom - top, (right - left) * 2 / max(len(text), 1))
        rank = (size, confidence)
        key = text.casefold()
        if key not in candidates or rank > candidates[key][0]:
            candidates[key] = (rank, text)
    ranked = [text for _, text in sorted(candidates.values(), reverse=True)]
    # Give labels and units some room beside the two most prominent fragments.
    return (ranked[:2] + sorted(ranked[2:], key=lambda text: text.isdecimal()))[:6]


def problem(code, message):
    from .store import StoreError

    return StoreError(code, message)


def normalized_image(source, mime):
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError:
        raise problem(503, "图片解码不可用，请安装本地图片依赖。") from None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(source), formats=list(FORMATS)) as original:
                fmt = original.format
                if mime != FORMATS[fmt]:
                    raise problem(415, "图片格式与上传类型不一致。")
                if original.width * original.height > MAX_PIXELS:
                    raise problem(413, "解码尺寸超过 2400 万像素。")
                if getattr(original, "n_frames", 1) != 1:
                    raise problem(415, "请上传一张静态图片。")
                original.verify()
            with Image.open(io.BytesIO(source), formats=[fmt]) as original:
                upright = ImageOps.exif_transpose(original)
                upright.load()
                clean = upright.convert("RGBA" if "A" in upright.getbands() and fmt != "JPEG" else "RGB")
                clean.info.clear()
                result = io.BytesIO()
                options = {"quality": 92} if fmt in ("JPEG", "WEBP") else {"compress_level": 3}
                clean.save(result, format=fmt, **options)
                return result.getvalue(), clean.width, clean.height
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise problem(413, "解码尺寸超过 2400 万像素。") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise problem(422, "无法解码此图片，请提供完整的 JPEG、PNG 或 WebP。") from None


def validate_and_link(db, battery, fid, refs, message_id=None):
    """Caller owns the feedback transaction. A failed reference rolls the whole write back."""
    for ref in refs or []:
        if hasattr(ref, "model_dump"):
            ref = ref.model_dump()
        item = db.execute(
            """SELECT 1 FROM attachment_confirmations c JOIN owner_attachments a ON a.id=c.attachment_id
               WHERE a.id=? AND a.battery_id=? AND c.version=?""",
            (ref["id"], battery, ref["version"]),
        ).fetchone()
        if item is None:
            raise problem(422, "附件不可用或指定字段版本未经本人确认。")
        db.execute(
            """INSERT INTO feedback_attachment_links(feedback_id,attachment_id,version,message_id)
               VALUES(?,?,?,?) ON CONFLICT(feedback_id,attachment_id,version) DO NOTHING""",
            (fid, ref["id"], ref["version"], message_id),
        )


def feedback_materials(db, fid):
    rows = db.execute(
        """SELECT a.id,a.status,c.version,c.fields,l.message_id
           FROM feedback_attachment_links l JOIN owner_attachments a ON a.id=l.attachment_id
           JOIN attachment_confirmations c ON c.attachment_id=a.id AND c.version=l.version
           WHERE l.feedback_id=? ORDER BY l.rowid""",
        (fid,),
    )
    return [
        {
            **dict(row),
            "fields": json.loads(row["fields"]),
            "owner_image_url": f"/api/owner/attachments/{row['id']}/image",
        }
        for row in rows
    ]


def _run_engine(connection):
    """A native decoder or model that stalls can be stopped without blocking the API or the queue."""
    engine = None
    with connection:
        while True:
            try:
                data = connection.recv_bytes()
            except EOFError:
                return
            try:
                if engine is None:
                    from rapidocr_onnxruntime import RapidOCR

                    engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
                lines, fields = read_document(data, engine)
                connection.send(("ok", lines, fields))
            except ImportError:
                connection.send(("unavailable", [], []))
            except Exception:
                connection.send(("failed", [], []))


class AttachmentService:
    def __init__(self, store):
        self.store = store
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.engine_process = self.channel = None
        self.timeout = max(1, min(int(os.environ.get("BATTERY_OCR_TIMEOUT_SECONDS", "30")), 120))
        if os.environ.get("BATTERY_OCR_DISABLED") != "1" and importlib.util.find_spec("rapidocr_onnxruntime"):
            self._refresh_unreadable_drafts()
        self.thread = threading.Thread(target=self._work, name="battery-local-ocr", daemon=True)
        self.thread.start()

    def _refresh_unreadable_drafts(self):
        # Queue old misses once, keeping the original upload ID and any confirmed evidence intact.
        with self.store.lock, self.store.db as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO settings(key,value) VALUES(?, '1')",
                (f"dashboard_ocr_drafts_v{READER_REVISION}",),
            )
            if inserted.rowcount:
                db.execute(
                    """UPDATE owner_attachments SET status='queued',detail='',lease_until=0
                       WHERE status='unreadable' AND created>=? AND NOT EXISTS(
                         SELECT 1 FROM attachment_confirmations c WHERE c.attachment_id=owner_attachments.id)""",
                    (time.time() - DRAFT_DAYS * 86400,),
                )

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join()
        self._stop_engine()

    def _stop_engine(self):
        if self.channel:
            self.channel.close()
            self.channel = None
        if self.engine_process:
            if self.engine_process.is_alive():
                self.engine_process.terminate()
            self.engine_process.join()
            self.engine_process.close()
            self.engine_process = None

    def _recognize(self, row):
        if os.environ.get("BATTERY_OCR_DISABLED") == "1":
            return "unavailable", [], []
        short, long = sorted((row["width"], row["height"]))
        if short < 12 or long > short * 24:
            # A panorama or pixel strip has no usable label context within the OCR input resolution.
            return "ok", [], []
        if self.engine_process is None:
            context = multiprocessing.get_context("spawn")
            self.channel, child = context.Pipe()
            self.engine_process = context.Process(target=_run_engine, args=(child,), daemon=True)
            try:
                self.engine_process.start()
            except (OSError, RuntimeError):
                self.channel.close()
                self.engine_process.close()
                self.engine_process = self.channel = None
                raise
            finally:
                child.close()
        try:
            deadline = time.monotonic() + self.timeout
            self.channel.send_bytes(row["image"])
            while time.monotonic() < deadline and not self.stop.is_set():
                if self.channel.poll(0.1):
                    return self.channel.recv()
            self._stop_engine()
            return ("interrupted" if self.stop.is_set() else "timeout"), [], []
        except (OSError, EOFError):
            self._stop_engine()
            return "failed", [], []

    def _vision_fields(self, aid):
        row = self.store.db.execute(
            "SELECT model,readings FROM attachment_vision WHERE attachment_id=?", (aid,)
        ).fetchone()
        if not row:
            return [], []
        from .qwen_vision import VISION_TO_FIELD
        from .label_ocr import FIELD_LABELS

        readings = json.loads(row["readings"])
        extra = []
        seen = set()
        for item in readings:
            kind = item.get("kind")
            if not kind:
                # Backward-compatible fallback by label when kind wasn't saved in older DB rows.
                by_label = {
                    "电压": "voltage", "额定容量": "capacity", "电量": "battery", "型号": "model",
                    "显示故障码": "fault_code", "输入电压": "input_voltage", "输入电流": "input_current",
                    "输入频率": "input_frequency", "输出电压": "output_voltage", "输出电流": "output_current",
                    "速度": "speed", "挡位": "gear", "总里程": "odometer", "小计里程": "trip", "转速": "rpm",
                }
                kind = by_label.get(item.get("label", ""))
            field_key = VISION_TO_FIELD.get(kind or "")
            if not field_key or field_key in seen:
                continue
            seen.add(field_key)
            entry = {
                "key": field_key,
                "base_key": field_key,
                "label": FIELD_LABELS.get(field_key, item.get("label") or field_key),
                "value": str(item.get("value", "")).strip(),
                "unit": str(item.get("unit", "")).strip(),
                "source": "vision",
            }
            if field_key == "gear":
                entry["semantic"] = "gear"
            extra.append(entry)
        return readings, extra

    @staticmethod
    def _classify_photo(status, fields, lines):
        keys = {f.get("base_key", f.get("key", "")) for f in fields}
        if keys & {"display_reading_left", "display_reading_center", "display_reading_right",
                   "display_percent", "soc", "fault_code", "speed", "gear", "odometer", "trip", "rpm"}:
            return "dashboard"
        if keys & {"model", "rated_voltage", "capacity", "input_voltage", "input_current",
                   "input_frequency", "output_voltage", "output_current"}:
            return "label"
        if status == "unreadable" and not lines:
            return "appearance"
        return "other"

    def metadata(self, row, version=None):
        if row is None:
            raise problem(404, "找不到此图片。")
        data = dict(row)
        for key in ("owner_key", "source_hash"):
            data.pop(key, None)
        clause = "" if version is None else " AND version=?"
        args = (data["id"],) if version is None else (data["id"], version)
        confirmed = self.store.db.execute(
            "SELECT version,fields FROM attachment_confirmations WHERE attachment_id=?"
            + clause
            + " ORDER BY version DESC LIMIT 1",
            args,
        ).fetchone()
        ocr_fields = json.loads(data["fields"])
        vision_readings, vision_fields = self._vision_fields(data["id"])
        if confirmed:
            data["fields"] = json.loads(confirmed["fields"])
        else:
            merged = list(ocr_fields)
            existing_keys = {f.get("base_key", f.get("key")) for f in merged}
            for vf in vision_fields:
                if vf["key"] not in existing_keys:
                    merged.append(vf)
                    existing_keys.add(vf["key"])
            data["fields"] = merged
        data["lines"] = json.loads(data["lines"])
        data["text_preview"] = text_preview(data["lines"])
        data["confirmed_version"] = confirmed["version"] if confirmed else None
        data["retryable"] = data["status"] == "failed" and confirmed is None
        data["image_url"] = f"/api/owner/attachments/{data['id']}/image"
        data["photo_kind"] = self._classify_photo(data["status"], data["fields"], data["lines"])
        if vision_readings:
            data["vision_readings"] = vision_readings
        return data

    def find(self, battery, owner, request_id):
        return self.store.db.execute(
            f"SELECT {META} FROM owner_attachments WHERE battery_id=? AND owner_key=? AND request_id=?",
            (battery, owner, request_id),
        ).fetchone()

    def upload(self, battery, owner, request_id, mime, source):
        digest = hashlib.sha256(source).hexdigest()
        with self.store.lock:
            existing = self.find(battery, owner, request_id)
            if existing:
                if digest != existing["source_hash"]:
                    raise problem(409, "该请求号已用于另一张图片。")
                if mime != existing["mime"]:
                    raise problem(415, "图片格式与上传类型不一致。")
                return self.metadata(existing)
        clean, width, height = normalized_image(source, mime)
        with self.store.lock, self.store.db as db:
            db.execute(
                """INSERT INTO owner_attachments
                   (id,battery_id,owner_key,request_id,source_hash,mime,width,height,image,status,created)
                   VALUES(?,?,?,?,?,?,?,?,?,'queued',?)
                   ON CONFLICT(battery_id,owner_key,request_id) DO NOTHING""",
                (
                    "IMG-" + uuid.uuid4().hex,
                    battery,
                    owner,
                    request_id,
                    digest,
                    mime,
                    width,
                    height,
                    clean,
                    time.time(),
                ),
            )
            row = self.find(battery, owner, request_id)
            if row["source_hash"] != digest:
                raise problem(409, "该请求号已用于另一张图片。")
            result = self.metadata(row)
        self.wake.set()
        return result

    def owned(self, aid, batteries, owner, columns=META):
        row = self.store.db.execute(
            f"SELECT {columns} FROM owner_attachments WHERE id=? AND owner_key=?", (aid, owner)
        ).fetchone()
        if row is None or row["battery_id"] not in batteries:
            raise problem(404, "找不到此图片。")
        return row

    def confirm(self, aid, batteries, owner, key, values):
        body = json.dumps(values, ensure_ascii=False, sort_keys=True)
        with self.store.lock, self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.owned(aid, batteries, owner)
            prior = db.execute(
                "SELECT version,request_body FROM attachment_confirmations WHERE attachment_id=? AND request_id=?",
                (aid, key),
            ).fetchone()
            if prior:
                if body != prior["request_body"]:
                    raise problem(409, "该确认请求号已用于其他内容。")
                return self.metadata(row, prior["version"])
            if row["status"] not in ("ready", "unreadable", "failed"):
                raise problem(409, "图片仍在解析，请等待结果后再确认。")
            fields = self.metadata(row)["fields"]
            if set(values) - {f["key"] for f in fields}:
                raise problem(422, "只能修正此图中已识别的字段。")
            for field in fields:
                field.setdefault("original_value", field["value"])
                field["value"] = values.get(field["key"], field["value"])
                field["corrected"] = field["value"] != field["original_value"]
            version = db.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM attachment_confirmations WHERE attachment_id=?",
                (aid,),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO attachment_confirmations VALUES(?,?,?,?,?)",
                (aid, version, key, body, json.dumps(fields, ensure_ascii=False)),
            )
            return self.metadata(row, version)

    def retry(self, aid, batteries, owner, key):
        with self.store.lock, self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            state = self.metadata(self.owned(aid, batteries, owner))
            if db.execute(
                "SELECT 1 FROM attachment_retries WHERE attachment_id=? AND request_id=?", (aid, key)
            ).fetchone():
                return state
            if not state["retryable"]:
                raise problem(409, "仅未确认的处理失败图片可以重新识别。")
            db.execute("INSERT INTO attachment_retries VALUES(?,?)", (aid, key))
            db.execute(
                "UPDATE owner_attachments SET status='queued',detail='',lease_until=0 WHERE id=?", (aid,)
            )
            result = self.metadata(self.owned(aid, batteries, owner))
        self.wake.set()
        return result

    def _claim(self):
        now = time.time()
        with self.store.lock, self.store.db as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT id,image,width,height FROM owner_attachments WHERE status='queued'
                                OR (status='processing' AND lease_until<?) ORDER BY created LIMIT 1""",
                (now,),
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE owner_attachments SET status='processing',lease_until=? WHERE id=?",
                    (now + self.timeout + 15, row["id"]),
                )
            return row

    def _work(self):
        next_cleanup = 0
        while not self.stop.is_set():
            if time.time() >= next_cleanup:
                with self.store.lock, self.store.db as db:
                    db.execute(
                        """DELETE FROM owner_attachments WHERE created<? AND NOT EXISTS(
                                  SELECT 1 FROM feedback_attachment_links l WHERE l.attachment_id=owner_attachments.id)""",
                        (time.time() - DRAFT_DAYS * 86400,),
                    )
                next_cleanup = time.time() + 3600
            row = self._claim()
            if row is None:
                self.wake.wait(3)
                self.wake.clear()
                continue
            try:
                result, lines, fields = self._recognize(row)
            except Exception:
                result, lines, fields = "failed", [], []
            outcomes = {
                "ok": ("ready", "请对照原图核对字段。")
                if fields
                else ("unreadable", "已接收，未读出可靠字段，可作为人工核查材料。"),
                "unavailable": ("failed", "本地文字识别未启用，图片可交人工查看。"),
                "failed": ("failed", "本地文字识别处理失败，图片可交人工查看。"),
                "timeout": ("failed", "本地识别超时，图片可交人工查看。"),
                "interrupted": ("queued", "服务恢复后继续解析。"),
            }
            status, detail = outcomes[result]
            if lines and any(line.get("weak_detail") for line in lines):
                detail = (
                    "部分文字边缘不清。请对照原图核对可读字段。"
                    if fields
                    else "文字边缘不清，未取得可靠字段。可查看识别原文或作为人工材料提交。"
                )
            with self.store.lock, self.store.db as db:
                db.execute(
                    "UPDATE owner_attachments SET status=?,detail=?,lines=?,fields=?,lease_until=0 WHERE id=?",
                    (
                        status,
                        detail,
                        json.dumps(lines, ensure_ascii=False),
                        json.dumps(fields, ensure_ascii=False),
                        row["id"],
                    ),
                )
