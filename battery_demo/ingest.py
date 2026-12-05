"""Column mapping preview and quality report for imported telemetry files.

Reading a source file only produces a report, normalized rows and a spot check.
Scoring risk, creating a replay and writing to the database are separate,
authorized steps. A file whose source is not yet verified stays in the import
area.

    python -m battery_demo.ingest path/to/file.csv --verified
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

SCHEMA = "battery.import.preview.v1"
REQUIRED = ("ts", "battery_id", "soc", "pack_voltage", "current", "temperature")
OPTIONAL = ("mode", "cell_voltage")
LIMITS = {
    "soc": (0, 100),
    "temperature": (-40, 125),
    "pack_voltage": (5, 1000),
    "current": (-200, 200),
    "cell_voltage": (0.5, 5),
}
ALIASES = {
    "ts": ("ts", "timestamp", "time", "record_time", "datetime", "date_time", "时间", "时间戳", "记录时间"),
    "battery_id": (
        "battery_id", "device_id", "pack_id", "battery", "sn", "电池编号", "设备编号", "电池id",
    ),
    "mode": ("mode", "status", "state", "工况", "状态"),
    "soc": ("soc", "soc_pct", "soc_percent", "soc(%)", "soc%", "电量", "荷电状态"),
    "pack_voltage": (
        "pack_voltage", "pack_voltage_v", "voltage", "total_voltage", "pack_v", "组压", "总压", "总电压", "电压",
    ),
    "current": ("current", "current_a", "curr", "电流"),
}
MODES = {
    "charge": "charge", "charging": "charge", "充电": "charge",
    "idle": "idle", "rest": "idle", "静置": "idle",
    "discharge": "discharge", "discharging": "discharge", "放电": "discharge",
}
PATTERNS = (
    ("temperature", re.compile(r"^(?:temp|temperature|t|温度)[_\-]?(\d+)(?:[_\-]?c|℃)?$")),
    ("cell_voltage", re.compile(r"^(?:cell_voltage|cellvoltage|cell_v|cellv|cell|单体电压)[_\-]?(\d+)(?:[_\-]?v)?$")),
)
TIME_FORMATS = ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M")
ENCODINGS = ("utf-8-sig", "gb18030")
MAX_REJECTED_LISTED = 50
SPOT_CHECK_ROWS = 10


class IngestError(Exception):
    """The source file cannot be read as telemetry."""


def _normalize(name):
    return str(name or "").strip().lower().replace(" ", "").replace("（", "(").replace("）", ")")


def map_columns(columns, mapping=None):
    """Return ({standard field: column name}, unmapped columns, conflicting columns).

    Aliases and numbering patterns propose a mapping; an explicit mapping
    overrides it column by column.
    """
    aliases = {alias: field for field, names in ALIASES.items() for alias in map(_normalize, names)}
    result, unmapped, conflicts = {}, [], []
    for column in columns:
        name = _normalize(column)
        field = aliases.get(name) or aliases.get(re.sub(r"\(.*?\)$", "", name))
        if field is None:
            field = next(
                (f"{group}_{match.group(1)}" for group, pattern in PATTERNS if (match := pattern.match(name))),
                None,
            )
        if field is None:
            unmapped.append(column)
        elif field in result:
            conflicts.append(column)
        else:
            result[field] = column
    for field, column in (mapping or {}).items():
        if column not in columns:
            raise IngestError(f"列映射指向不存在的列：{column}")
        for previous_field, previous in list(result.items()):
            if previous == column and previous_field != field:
                del result[previous_field]
                unmapped.append(previous)
        if field in result and result[field] != column:
            unmapped.append(result[field])
        result[field] = column
        if column in unmapped:
            unmapped.remove(column)
    return result, unmapped, conflicts


def _read_text(path):
    data = Path(path).read_bytes()
    for encoding in ENCODINGS:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise IngestError("无法识别文件编码，请另存为 UTF-8 或 GB18030 的 CSV")


def _parse_time(text):
    value = (text or "").strip()
    if not value:
        return None, False
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        for pattern in TIME_FORMATS:
            try:
                moment = datetime.strptime(value, pattern)
            except ValueError:
                continue
            break
        else:
            return None, False
    naive = moment.tzinfo is None
    return (moment.replace(tzinfo=timezone.utc) if naive else moment.astimezone(timezone.utc)), naive


def _number(field, text):
    value = (text or "").strip().replace(",", "")
    if not value:
        return None, f"missing_{field}"
    try:
        number = float(value)
    except ValueError:
        return None, f"invalid_{field}"
    low, high = LIMITS[field]
    return (number, None) if low <= number <= high else (None, f"out_of_range_{field}")


def _load(path, mapping):
    """Return (frames, rejected, facts). Every frame keeps its source row number."""
    text, encoding = _read_text(path)
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames:
        raise IngestError("文件没有表头行")
    fields, unmapped, conflicts = map_columns(reader.fieldnames, mapping)
    groups = {
        "temperature": sorted(
            (name for name in fields if name.startswith("temperature_")), key=lambda n: int(n.rsplit("_", 1)[1])
        ),
        "cell_voltage": sorted(
            (name for name in fields if name.startswith("cell_voltage_")), key=lambda n: int(n.rsplit("_", 1)[1])
        ),
    }

    def get(field):
        column = fields.get(field)
        return reader_row.get(column) if column is not None else None

    frames, rejected, seen = [], [], set()
    naive_count, coverage = 0, Counter()
    while True:
        try:
            reader_row = next(reader)
        except StopIteration:
            break
        except csv.Error as error:
            raise IngestError(f"第 {reader.line_num} 行附近无法按 CSV 解析：{error}") from None
        number = reader.line_num
        reasons = []
        moment, naive = _parse_time(get("ts"))
        naive_count += naive
        if moment is None:
            reasons.append("invalid_ts")
        values = {"battery_id": (get("battery_id") or "").strip() or None}
        if values["battery_id"] is None:
            reasons.append("missing_battery_id")
        for field in ("soc", "pack_voltage", "current"):
            values[field], reason = _number(field, get(field))
            if reason:
                reasons.append(reason)
        for group, names in groups.items():
            readings = []
            for name in names:
                value, reason = _number(group, reader_row.get(fields[name]))
                readings.append(value)
                if reason:
                    reasons.append(reason)
            values[group] = readings if names and all(value is not None for value in readings) else None
        raw_mode = (get("mode") or "").strip().lower()
        mode = MODES.get(raw_mode, "unknown")
        if not reasons:
            key = (values["battery_id"], moment)
            if key in seen:
                reasons.append("duplicate_key")
        if reasons:
            rejected.append({"row": number, "reasons": reasons})
            continue
        seen.add(key)
        for field in REQUIRED:
            coverage[field] += 1
        if values["cell_voltage"] is not None:
            coverage["cell_voltage"] += 1
        if mode != "unknown":
            coverage["mode"] += 1
        frames.append(
            {
                "source_row": number,
                "battery_id": values["battery_id"],
                "ts": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "mode": mode,
                "soc": values["soc"],
                "pack_voltage": values["pack_voltage"],
                "current": values["current"],
                "temperatures": values["temperature"],
                "cell_voltages": values["cell_voltage"],
            }
        )
    facts = {
        "encoding": encoding,
        "columns": list(reader.fieldnames),
        "fields": fields,
        "unmapped": unmapped,
        "conflicts": conflicts,
        "row_count": reader.line_num - 1,
        "naive_timestamps": naive_count,
        "coverage": coverage,
        "groups": groups,
    }
    return frames, rejected, facts


def _quality(frames, rejected, facts):
    series = {}
    for frame in frames:
        series.setdefault(frame["battery_id"], []).append(
            datetime.strptime(frame["ts"], "%Y-%m-%dT%H:%M:%SZ")
        )
    gaps, disorder = [], 0
    for moments in series.values():
        disorder += sum(b < a for a, b in zip(moments, moments[1:]))
        gaps.extend((b - a).total_seconds() for a, b in zip(sorted(moments), sorted(moments)[1:]))
    total = facts["row_count"] or 1
    duplicates = sum("duplicate_key" in item["reasons"] for item in rejected)
    coverage = {field: round(facts["coverage"][field] / total, 4) for field in REQUIRED + OPTIONAL}
    if not facts["groups"]["cell_voltage"]:
        coverage["cell_voltage"] = None
    stamps = [moment for moments in series.values() for moment in moments]
    return {
        "rows": facts["row_count"],
        "accepted": len(frames),
        "rejected": len(rejected),
        "first_ts": min(stamps).strftime("%Y-%m-%dT%H:%M:%SZ") if stamps else None,
        "last_ts": max(stamps).strftime("%Y-%m-%dT%H:%M:%SZ") if stamps else None,
        "duration_seconds": int((max(stamps) - min(stamps)).total_seconds()) if stamps else None,
        "device_count": len(series),
        "devices": sorted(series),
        "sample_interval_seconds": {
            "min": min(gaps, default=None),
            "median": median(gaps) if gaps else None,
            "max": max(gaps, default=None),
            "histogram": {
                "<=1s": sum(0 < gap <= 1.5 for gap in gaps),
                "<=5s": sum(1.5 < gap <= 5 for gap in gaps),
                "<=60s": sum(5 < gap <= 60 for gap in gaps),
                ">60s": sum(gap > 60 for gap in gaps),
            },
        },
        "out_of_order_rows": disorder,
        "duplicate_count": duplicates,
        "duplicate_rate": round(duplicates / total, 4),
        "coverage": coverage,
        "naive_timestamp_rows": facts["naive_timestamps"],
        "rejected_by_reason": dict(sorted(Counter(
            reason for item in rejected for reason in item["reasons"]
        ).items())),
        "rejected_rows": rejected[:MAX_REJECTED_LISTED],
        "temperature_probes": len(facts["groups"]["temperature"]),
        "cell_count": len(facts["groups"]["cell_voltage"]),
    }


def preview(path, mapping=None, source=None):
    """Describe one source file. Frames are available through load_frames()."""
    path = Path(path)
    if path.suffix.lower() in {".xlsx", ".xls", ".xlsm"}:
        raise IngestError("暂不支持 Excel，请先另存为 CSV；保留工作表引用的导入在待办清单中")
    frames, rejected, facts = _load(path, mapping)
    missing = [
        field for field in REQUIRED
        if not any(name == field or name.startswith(field + "_") for name in facts["fields"])
    ]
    reasons = []
    if missing:
        reasons.append("missing_required_columns")
    if facts["conflicts"]:
        reasons.append("mapping_conflicts")
    if rejected:
        reasons.append("rejected_rows")
    if not frames:
        reasons.append("no_accepted_rows")
    if facts["naive_timestamps"]:
        reasons.append("naive_timestamps")
    if not (source or {}).get("verified"):
        reasons.append("source_unverified")
    status = "blocked" if set(reasons) & {"missing_required_columns", "no_accepted_rows"} else (
        "unverified_source" if "source_unverified" in reasons else ("needs_attention" if reasons else "ready")
    )
    data = path.read_bytes()
    return {
        "schema_version": SCHEMA,
        "status": status,
        "status_reasons": reasons,
        "file": {
            "name": path.name,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "encoding": facts["encoding"],
            "columns": facts["columns"],
        },
        "source": source,
        "mapping": facts["fields"],
        "unmapped_columns": facts["unmapped"],
        "conflicting_columns": facts["conflicts"],
        "missing_required": missing,
        "report": _quality(frames, rejected, facts),
    }


def load_frames(path, mapping=None):
    """Return normalized frames for an accepted file; each keeps its source row number."""
    frames, _, _ = _load(Path(path), mapping)
    return frames


def spot_check(path, mapping=None, count=SPOT_CHECK_ROWS):
    """Return raw and normalized values for evenly spaced accepted rows.

    Fewer than ten accepted rows are checked in full.
    """
    path = Path(path)
    frames = load_frames(path, mapping)
    if len(frames) > count:
        step = len(frames) / count
        frames = [frames[min(int(index * step), len(frames) - 1)] for index in range(count)]
    wanted = {frame["source_row"] for frame in frames}
    rows = {}
    reader = csv.DictReader(io.StringIO(_read_text(path)[0], newline=""))
    while True:
        try:
            row = next(reader)
        except StopIteration:
            break
        if reader.line_num in wanted:
            rows[reader.line_num] = row
    return [
        {"source_row": frame["source_row"], "raw": rows.get(frame["source_row"]), "normalized": frame}
        for frame in frames
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成导入列映射预览与质量报告")
    parser.add_argument("path")
    parser.add_argument("--verified", action="store_true", help="来源已经核实")
    parser.add_argument("--origin", default="", help="来源说明，例如：老师样例")
    parser.add_argument("--json", action="store_true", help="只输出 JSON 报告")
    parser.add_argument("--spot-check", action="store_true", help="附带抽样对账行")
    config = parser.parse_args(argv)
    source = {"origin": config.origin, "verified": config.verified}
    try:
        report = preview(config.path, source=source)
        if config.spot_check:
            report["spot_check"] = spot_check(config.path)
    except (IngestError, OSError) as error:
        if config.json:
            print(json.dumps({"status": "error", "message": str(error)}, ensure_ascii=False))
        else:
            print(f"无法读取：{error}")
        return 2
    if config.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        quality = report["report"]
        print(
            f"{report['file']['name']}：{report['status']}（{'、'.join(report['status_reasons']) or '无'}）\n"
            f"  接受 {quality['accepted']} 行，拒绝 {quality['rejected']} 行，设备 {quality['device_count']} 个\n"
            f"  时间 {quality['first_ts']} 至 {quality['last_ts']}，采样间隔中位数 "
            f"{quality['sample_interval_seconds']['median']} 秒\n"
            f"  未映射列：{'、'.join(report['unmapped_columns']) or '无'}"
        )
    return 0 if report["status"] in {"ready", "needs_attention"} else 1


if __name__ == "__main__":
    sys.exit(main())
