"""Column mapping preview and quality report for imported telemetry files.

Reading a source file only produces a report, normalized rows and a spot check.
Scoring risk, creating a replay and writing to the database are separate,
authorized steps. A file whose source is not yet verified stays in the import
area.

    python -m battery_demo.ingest path/to/file.csv --verified --spot-check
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from . import xlsx_reader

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
SCALARS = ("soc", "pack_voltage", "current")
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
    ("temperature", re.compile(r"^(?:temp|temperature|t|温度)[_\-]?(\d+)(?:[_\-]?(c|f|k))?$")),
    ("cell_voltage", re.compile(
        r"^(?:cell_voltage|cellvoltage|cell_v|cellv|cell|单体电压)[_\-]?(\d+)(?:[_\-]?(v|mv))?$"
    )),
)
GROUP_ROOTS = {"temperature": "temperature", "cell_voltage": "cell_voltage"}
TIME_FORMATS = ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M")
ENCODINGS = ("utf-8-sig", "gb18030")
MAX_REJECTED_LISTED = 50
SPOT_CHECK_ROWS = 10

# Normalized output is always in the canonical unit. Source units are read from
# the column name ("电流(mA)", "current_a", "temp_1_f"); the conversions listed
# here are applied automatically and any other unit has to be confirmed by hand.
CANONICAL_UNITS = {"soc": "%", "current": "a", "pack_voltage": "v", "temperature": "c", "cell_voltage": "v"}
UNIT_FACTORS = {
    "soc": {"%": 1.0},
    "current": {"a": 1.0, "ma": 0.001},
    "pack_voltage": {"v": 1.0, "mv": 0.001},
    "cell_voltage": {"v": 1.0, "mv": 0.001},
    "temperature": {"c": 1.0},
}
UNIT_LABELS = {"%": "%", "a": "A", "ma": "mA", "v": "V", "mv": "mV", "c": "℃"}
UNIT_SPELLINGS = {
    "%": "%", "％": "%", "pct": "%", "percent": "%",
    "a": "a", "amp": "a", "amps": "a", "安": "a", "安培": "a",
    "ma": "ma", "毫安": "ma",
    "v": "v", "volt": "v", "volts": "v", "伏": "v", "伏特": "v",
    "mv": "mv", "毫伏": "mv",
    "c": "c", "℃": "c", "°c": "c", "摄氏度": "c",
}
SUFFIX_UNITS = {
    "current": (("_ma", "ma"), ("_a", "a")),
    "pack_voltage": (("_mv", "mv"), ("_v", "v")),
    "soc": (("_pct", "%"), ("_percent", "%"), ("%", "%")),
}


class IngestError(Exception):
    """The source file cannot be read as telemetry."""


def _normalize(name):
    return str(name or "").strip().lower().replace(" ", "").replace("（", "(").replace("）", ")")


def _split_unit(name):
    """Split "电流(ma)" into ("电流", "ma"); a name without a bracketed part has no unit."""
    match = re.match(r"^(.*?)\(([^()]*)\)$", name)
    return (match.group(1), match.group(2)) if match else (name, None)


def _unit(text):
    if text is None:
        return None
    text = text.strip().lower()
    if "%" in text or "％" in text:
        return "%"
    return UNIT_SPELLINGS.get(text, text)


def _suffix_unit(field, name):
    return next((unit for suffix, unit in SUFFIX_UNITS.get(field, ()) if name.endswith(suffix)), None)


def _alias_table():
    table = {}
    for field, names in ALIASES.items():
        for alias in names:
            bare, bracketed = _split_unit(_normalize(alias))
            table[bare] = (field, _unit(bracketed) or _suffix_unit(field, bare))
    return table


ALIAS_TABLE = _alias_table()


def _identify(column):
    """Return (standard field, source unit or None) for one column, or None when unrecognized."""
    bare, bracketed = _split_unit(_normalize(column))
    entry = ALIAS_TABLE.get(bare)
    if entry:
        field, unit = entry
    else:
        for group, pattern in PATTERNS:
            match = pattern.match(bare)
            if match:
                field, unit = f"{group}_{match.group(1)}", _unit(match.group(2))
                break
        else:
            return None
    return field, (_unit(bracketed) if bracketed is not None else unit)


def _check_field(field):
    if field in ALIASES or any(
        field.startswith(f"{root}_") and field[len(root) + 1:].isdigit() for root in GROUP_ROOTS
    ):
        return
    raise IngestError(f"未知的字段：{field}")


def map_columns(columns, mapping=None):
    """Return ({standard field: column name}, unmapped columns, conflicting columns).

    Aliases and numbering rules propose a mapping; an explicit mapping
    overrides it column by column and settles that field, so its losing
    candidates no longer count as conflicts. A single probe mapped by hand
    ("temperature": "probe") becomes the first probe.
    """
    candidates = {}
    for column in columns:
        found = _identify(column)
        if found:
            candidates[column] = found[0]
    result = {}
    for column, field in candidates.items():
        result.setdefault(field, column)
    for field, column in (mapping or {}).items():
        field = f"{GROUP_ROOTS[field]}_1" if field in GROUP_ROOTS else field
        _check_field(field)
        if column not in columns:
            raise IngestError(f"列映射指向不存在的列：{column}")
        result[field] = column
    unmapped = [column for column in columns if column not in result.values()]
    settled = set((mapping or {}).values())
    conflicts = [
        column for column in unmapped
        if candidates.get(column) in result and result[candidates[column]] not in settled
    ]
    return result, unmapped, conflicts


def _root(field):
    """temperature_2 → temperature; scalar fields map to themselves."""
    return field.rsplit("_", 1)[0] if field.startswith(("temperature_", "cell_voltage_")) else field


def _read_text(path):
    data = Path(path).read_bytes()
    for encoding in ENCODINGS:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise IngestError("无法识别文件编码，请另存为 UTF-8 或 GB18030 的 CSV")


def _parse_time(text):
    """Return (UTC moment rounded to milliseconds, naive). Naive stamps are taken as UTC."""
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
    moment = moment.replace(tzinfo=timezone.utc) if naive else moment.astimezone(timezone.utc)
    milliseconds = (moment.microsecond + 500) // 1000
    moment = moment.replace(microsecond=0)
    return (moment + timedelta(seconds=1) if milliseconds == 1000 else moment.replace(microsecond=milliseconds * 1000)), naive


def _format_ts(moment):
    # Whole seconds keep the "YYYY-MM-DDTHH:MM:SSZ" form; fractional stamps keep milliseconds.
    return moment.strftime("%Y-%m-%dT%H:%M:%S") + (f".{moment.microsecond // 1000:03d}" if moment.microsecond else "") + "Z"


def _parse_ts(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _value(field, text, factor):
    """Parse, convert to the canonical unit, then check the range."""
    value = (text or "").strip().replace(",", "")
    if not value:
        return None, f"missing_{field}"
    try:
        number = float(value)
    except ValueError:
        return None, f"invalid_{field}"
    number = round(number * factor, 10)
    low, high = LIMITS[field]
    return (number, None) if low <= number <= high else (None, f"out_of_range_{field}")


def _units(fields, overrides):
    """Resolve (factor by field, report by column, unconfirmed {field: column})."""
    overrides = {key: value for key, value in (overrides or {}).items()}
    for key, text in overrides.items():
        root = GROUP_ROOTS.get(key, key)
        if root not in UNIT_FACTORS:
            raise IngestError(f"字段 {key} 没有单位可以确认")
        unit = _unit(text)
        if unit not in UNIT_FACTORS[root]:
            supported = "、".join(UNIT_LABELS[item] for item in UNIT_FACTORS[root])
            raise IngestError(f"字段 {key} 不支持单位 {text}，可确认的单位：{supported}")
        overrides[key] = unit
    factors, report, unconfirmed = {}, {}, {}
    for field, column in fields.items():
        root = _root(field)
        if root not in CANONICAL_UNITS:
            continue
        detected = _identify(column)
        unit = overrides.get(field) or overrides.get(root) or (detected[1] if detected else None) or CANONICAL_UNITS[root]
        factor = UNIT_FACTORS[root].get(unit)
        if factor is None:
            unconfirmed[field] = column
            continue
        factors[field] = factor
        report[column] = {"field": field, "unit": UNIT_LABELS[unit], "factor": factor}
    return factors, report, unconfirmed


def _records(reader):
    """Yield (first physical line of the record, row); a quoted line break no longer shifts counts."""
    reader.fieldnames  # read the header now so line numbers start from the first data record
    while True:
        try:
            done = reader.line_num
            row = next(reader)
        except StopIteration:
            return
        except csv.Error as error:
            raise IngestError(f"第 {reader.line_num} 行附近无法按 CSV 解析：{error}") from None
        yield done + 1, row


def _read_source_rows(path, sheet=None):
    """Return (columns, [(source_row, row_dict), ...], encoding, line_count, sheet_name, sheets)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".xls", ".xlsm"}:
        raise IngestError("暂不支持旧版 Excel（.xls/.xlsm），请另存为 .xlsx 或 CSV")
    if suffix == ".xlsx":
        try:
            headers, records, sheet_name, sheet_names = xlsx_reader.read_xlsx(path, sheet=sheet)
        except (ValueError, KeyError, OSError) as error:
            raise IngestError(f"无法读取 Excel 文件（{error}），请确认是有效的 .xlsx 或另存为 CSV") from None
        line_count = records[-1][0] if records else 1
        return headers, records, "xlsx", line_count, sheet_name, sheet_names
    text, encoding = _read_text(path)
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames:
        raise IngestError("文件没有表头行")
    rows = list(_records(reader))
    return list(reader.fieldnames), rows, encoding, reader.line_num, None, []


def _load(path, mapping, units=None, sheet=None):
    """Return (frames, rejected, facts). Every frame keeps the line its record starts on."""
    columns, source_rows, encoding, line_count, sheet_name, sheet_names = _read_source_rows(path, sheet=sheet)
    fields, unmapped, conflicts = map_columns(columns, mapping)
    factors, unit_report, unconfirmed = _units(fields, units)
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
    naive_count, coverage, records = 0, Counter(), 0
    for number, reader_row in source_rows:
        records += 1
        reasons = []
        moment, naive = _parse_time(get("ts"))
        naive_count += naive
        if moment is None:
            reasons.append("invalid_ts")
        values = {"battery_id": (get("battery_id") or "").strip() or None}
        if values["battery_id"] is None:
            reasons.append("missing_battery_id")
        for field in SCALARS:
            if field not in fields:
                values[field] = None
                reasons.append(f"missing_{field}")
            elif field not in factors:
                values[field] = None
                reasons.append(f"unconfirmed_unit_{field}")
            else:
                values[field], reason = _value(field, get(field), factors[field])
                if reason:
                    reasons.append(reason)
        for group, names in groups.items():
            readings = []
            for name in names:
                if name not in factors:
                    reasons.append(f"unconfirmed_unit_{group}")
                    continue
                value, reason = _value(group, reader_row.get(fields[name]), factors[name])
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
                "ts": _format_ts(moment),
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
        "columns": columns,
        "sheet_name": sheet_name,
        "sheets": sheet_names,
        "fields": fields,
        "unmapped": unmapped,
        "conflicts": conflicts,
        "records": records,
        "lines": line_count,
        "naive_timestamps": naive_count,
        "coverage": coverage,
        "groups": groups,
        "units": unit_report,
        "unconfirmed_units": unconfirmed,
    }
    return frames, rejected, facts


def _quality(frames, rejected, facts):
    series = {}
    for frame in frames:
        series.setdefault(frame["battery_id"], []).append(_parse_ts(frame["ts"]))
    gaps, disorder = [], 0
    for moments in series.values():
        disorder += sum(b < a for a, b in zip(moments, moments[1:]))
        gaps.extend((b - a).total_seconds() for a, b in zip(sorted(moments), sorted(moments)[1:]))
    total = facts["records"] or 1
    duplicates = sum("duplicate_key" in item["reasons"] for item in rejected)
    coverage = {field: round(facts["coverage"][field] / total, 4) for field in REQUIRED + OPTIONAL}
    if not facts["groups"]["cell_voltage"]:
        coverage["cell_voltage"] = None
    stamps = [moment for moments in series.values() for moment in moments]
    duration = (max(stamps) - min(stamps)).total_seconds() if stamps else None
    return {
        "rows": facts["records"],
        "lines": facts["lines"],
        "accepted": len(frames),
        "rejected": len(rejected),
        "first_ts": _format_ts(min(stamps)) if stamps else None,
        "last_ts": _format_ts(max(stamps)) if stamps else None,
        "duration_seconds": int(duration) if duration is not None and duration.is_integer() else duration,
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


def preview(path, mapping=None, source=None, units=None, sheet=None):
    """Describe one source file. Frames are available through load_frames()."""
    path = Path(path)
    frames, rejected, facts = _load(path, mapping, units, sheet=sheet)
    missing = [
        field for field in REQUIRED
        if not any(name == field or name.startswith(field + "_") for name in facts["fields"])
    ]
    reasons = []
    if missing:
        reasons.append("missing_required_columns")
    if facts["conflicts"]:
        reasons.append("mapping_conflicts")
    if facts["unconfirmed_units"]:
        reasons.append("unconfirmed_units")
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
    file_meta = {
        "name": path.name,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "encoding": facts["encoding"],
        "columns": facts["columns"],
    }
    if facts["sheet_name"] is not None:
        file_meta["sheet_name"] = facts["sheet_name"]
        file_meta["sheets"] = facts["sheets"]
    return {
        "schema_version": SCHEMA,
        "status": status,
        "status_reasons": reasons,
        "file": file_meta,
        "source": source,
        "mapping": facts["fields"],
        "units": facts["units"],
        "unconfirmed_units": facts["unconfirmed_units"],
        "unmapped_columns": facts["unmapped"],
        "conflicting_columns": facts["conflicts"],
        "missing_required": missing,
        "report": _quality(frames, rejected, facts),
    }


def load_frames(path, mapping=None, units=None, sheet=None):
    """Return normalized frames for an accepted file; each keeps the line its record starts on."""
    frames, _, _ = _load(Path(path), mapping, units, sheet=sheet)
    return frames


def spot_check(path, mapping=None, count=SPOT_CHECK_ROWS, units=None, sheet=None):
    """Return raw and normalized values for evenly spaced accepted rows.

    Fewer than ten accepted rows are checked in full.
    """
    path = Path(path)
    frames = load_frames(path, mapping, units, sheet=sheet)
    if len(frames) > count:
        step = len(frames) / count
        frames = [frames[min(int(index * step), len(frames) - 1)] for index in range(count)]
    wanted = {frame["source_row"] for frame in frames}
    _, source_rows, _, _, sheet_name, _ = _read_source_rows(path, sheet=sheet)
    rows = {number: row for number, row in source_rows if number in wanted}
    return [
        {
            "source_row": frame["source_row"],
            **({"sheet_name": sheet_name} if sheet_name is not None else {}),
            "raw": rows.get(frame["source_row"]),
            "normalized": frame,
        }
        for frame in frames
    ]


def _spot_lines(items, mapping):
    lines = [f"抽样对账 {len(items)} 行（原表值 → 规范化值）"]
    for item in items:
        raw, frame = item["raw"], item["normalized"]
        pairs = [
            (f"{mapping.get(field, field)}", raw.get(mapping.get(field, field)), frame[field])
            for field in ("ts", "battery_id", "mode", "soc", "pack_voltage", "current")
        ]
        lines.append(f"  第 {item['source_row']} 行")
        for column, before, after in pairs:
            lines.append(f"    {column}: {before} → {after}")
        for group, key in (("temperature", "temperatures"), ("cell_voltage", "cell_voltages")):
            names = sorted((name for name in mapping if name.startswith(group + "_")), key=_probe_order)
            if names and frame[key] is not None:
                sources = "、".join(f"{mapping[name]} {raw.get(mapping[name])}" for name in names)
                lines.append(f"    {sources} → {frame[key]}")
    return lines


def _probe_order(field):
    return int(field.rsplit("_", 1)[1])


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
        converted = [f"{column} {item['unit']} → {UNIT_LABELS[CANONICAL_UNITS[_root(item['field'])]]}（×{item['factor']}）"
                     for column, item in report["units"].items() if item["factor"] != 1]
        if converted:
            print("  单位换算：" + "；".join(converted))
        if report["unconfirmed_units"]:
            print("  单位待确认：" + "；".join(
                f"{field} ← {column}" for field, column in report["unconfirmed_units"].items()
            ) + "（用 units 参数确认后重新预览）")
        if config.spot_check:
            print("\n".join(_spot_lines(report["spot_check"], report["mapping"])))
    return 0 if report["status"] in {"ready", "needs_attention"} else 1


if __name__ == "__main__":
    sys.exit(main())
