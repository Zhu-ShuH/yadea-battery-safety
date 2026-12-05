"""Reproducible synthetic OCR regression on a real loopback server; no external images or model calls."""

import argparse
import hashlib
import io
import json
import math
import os
import platform
import socket
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battery_demo.app import create_app


def make_sample(kind, index, font):
    voltage = (48, 60, 72)[index % 3]
    if kind == "battery":
        lines = [
            ("型号: MX-" + str(300 + index), {"model": (f"MX-{300 + index}", "")}),
            (f"额定电压: {voltage} V", {"rated_voltage": (str(voltage), "V")}),
            (f"额定容量: {12 + index % 5}.8 Ah", {"capacity": (f"{12 + index % 5}.8", "Ah")}),
        ]
    elif kind == "charger":
        output = ("54.6", "67.2", "84.0")[index % 3]
        lines = [
            ("输入: 220 V 50 Hz", {"input_voltage": ("220", "V"), "input_frequency": ("50", "Hz")}),
            (f"输出: {output} V 2.5 A", {"output_voltage": (output, "V"), "output_current": ("2.5", "A")}),
        ]
    else:
        soc = str(40 + index)
        code = "E" + str(20 + index)
        lines = [(f"电量: {soc}%", {"soc": (soc, "%")}), (f"故障码: {code}", {"fault_code": (code, "")})]
    size = 36 + index % 4
    fnt = ImageFont.truetype(font, size)
    im = Image.new("RGB", (660, len(lines) * 75 + 50), (248, 248 - index % 5, 244))
    draw = ImageDraw.Draw(im)
    expected = {}
    for row, (line, keys) in enumerate(lines):
        x, y = 25 + index % 11, 16 + row * 75
        draw.text((x, y), line, fill="#101010", font=fnt)
        bounds = draw.textbbox((x, y), line, font=fnt)
        for key, (value, unit) in keys.items():
            expected[key] = {"value": value, "unit": unit, "bounds": bounds}
    transform = ("png", "rotated_jpeg", "compressed_jpeg", "webp")[index % 4]
    fmt = {"png": "PNG", "rotated_jpeg": "JPEG", "compressed_jpeg": "JPEG", "webp": "WEBP"}[transform]
    kwargs = {}
    if transform == "rotated_jpeg":
        im = im.transpose(Image.Transpose.ROTATE_90)
        exif = Image.Exif()
        exif[274] = 6
        kwargs["exif"] = exif
    if transform == "compressed_jpeg":
        w, h = im.size
        im = im.resize((w * 3 // 4, h * 3 // 4), Image.Resampling.LANCZOS)
        for item in expected.values():
            item["bounds"] = [round(v * 0.75) for v in item["bounds"]]
        kwargs["quality"] = 40
    out = io.BytesIO()
    im.save(out, fmt, **kwargs)
    return out.getvalue(), "image/" + fmt.lower(), transform, expected


def percentile(values, p):
    return round(sorted(values)[max(0, math.ceil(p * len(values)) - 1)], 4) if values else None


def run(client, key, data, mime, name, *, include_lines=False):
    start = time.perf_counter()
    response = client.post(
        "/api/owner/batteries/A01/attachments",
        params={"request_id": key},
        content=data,
        headers={"Content-Type": mime, "X-Filename": name},
    )
    accepted = time.perf_counter() - start
    response.raise_for_status()
    item = response.json()
    deadline = start + 90
    while item["status"] in ("queued", "processing") and time.perf_counter() < deadline:
        time.sleep(0.04)
        item = client.get("/api/owner/attachments/" + item["id"]).raise_for_status().json()
    result = {
        "id": item["id"],
        "status": item["status"],
        "accept_s": round(accepted, 4),
        "result_s": round(time.perf_counter() - start, 4),
        "fields": item["fields"],
    }
    if include_lines:
        result["lines"] = item["lines"]
    return result


def compare(expected, found):
    readings = {field["key"]: field for field in found}
    errors = []
    accepted_errors = 0
    for key, target in expected.items():
        field = readings.get(key)
        if not field:
            errors.append({"key": key, "reason": "missing"})
            continue
        left, top, right, bottom = field["box"]
        x0, y0, x1, y1 = target["bounds"]
        overlap = max(left, x0) < min(right, x1) and y0 <= (top + bottom) / 2 <= y1
        if field["value"] != target["value"] or field["unit"] != target["unit"] or not overlap:
            errors.append({"key": key, "reason": "value_unit_or_position", "actual": field})
            accepted_errors += 1
    for key in readings.keys() - expected.keys():
        accepted_errors += 1
        errors.append({"key": key, "reason": "unexpected"})
    return errors, accepted_errors


def measure(client, count, font):
    records, categories = [], {}
    cold, mime, _, _ = make_sample("battery", 0, font)
    first = run(client, "cold", cold, mime, "nameplate.png")
    for kind in ("battery", "charger", "dashboard"):
        rows = []
        for index in range(count):
            data, mime, transform, expected = make_sample(kind, index, font)
            result = run(client, f"{kind}-{index}", data, mime, "same-filename.jpg")
            errors, wrong = compare(expected, result["fields"])
            record = {
                **result,
                "group": kind,
                "index": index,
                "transform": transform,
                "sha256": hashlib.sha256(data).hexdigest(),
                "expected": expected,
                "errors": errors,
                "accepted_errors": wrong,
            }
            rows.append(record)
        records.extend(rows)
        total = sum(len(r["expected"]) for r in rows)
        missed = sum(e["reason"] == "missing" for r in rows for e in r["errors"])
        correct = total - sum(e["reason"] != "unexpected" for r in rows for e in r["errors"])
        categories[kind] = {
            "images": count,
            "expected_fields": total,
            "exact_fields": correct,
            "accepted_fields": sum(len(r["fields"]) for r in rows),
            "accepted_errors": sum(r["accepted_errors"] for r in rows),
            "missed": missed,
            "accept_p95_s": percentile([r["accept_s"] for r in rows], 0.95),
            "result_p95_s": percentile([r["result_s"] for r in rows], 0.95),
            "max_result_s": max(r["result_s"] for r in rows),
            "timeouts": sum(r["status"] in ("queued", "processing") for r in rows),
        }
    repeated = run(client, "renamed", cold, "image/png", "different-name.png")
    negatives = []
    base = Image.open(io.BytesIO(cold)).convert("RGB")
    blank = Image.new("RGB", base.size, "white")
    unrelated = blank.copy()
    ImageDraw.Draw(unrelated).text(
        (12, 12), "今天门店下午开门", font=ImageFont.truetype(font, 36), fill="black"
    )
    glare = base.copy()
    ImageDraw.Draw(glare).rectangle((0, 0, glare.width - 15, glare.height), fill="#ffffff")
    for label, img in [
        ("blank", blank),
        ("heavy blur", base.filter(ImageFilter.GaussianBlur(22))),
        ("unrelated text", unrelated),
        ("glare", glare),
    ]:
        out = io.BytesIO()
        img.save(out, "PNG")
        bad = run(client, "negative" + str(len(negatives)), out.getvalue(), "image/png", "same-filename.jpg")
        negatives.append({"case": label, "status": bad["status"], "accepted_fields": bad["fields"]})
    return {
        "source": "程序生成的排版对照图，同一模板变体；仅作本机回归，实物照片独立留出待补。",
        "environment": {
            "os": platform.platform(),
            "processor": platform.processor(),
            "logical_cpu": os.cpu_count(),
            "python": platform.python_version(),
            "font": str(font),
            "transport": "HTTP loopback via Uvicorn",
            "versions": {pkg: version(pkg) for pkg in ["rapidocr-onnxruntime", "onnxruntime", "Pillow"]},
        },
        "timing": "从客户端发送前至收到状态或字段，含本机回环、轮询等待。预热后每类独立计时。",
        "cold": first,
        "same_bytes_renamed_identical_fields": first["fields"] == repeated["fields"],
        "categories": categories,
        "negatives": negatives,
        "records": records,
    }


@contextmanager
def local_service():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        env = {
            "BATTERY_PASSWORD_LOGIN": "0",
            "BATTERY_STAFF_TOKEN": "benchmark-staff",
            "BATTERY_OWNER_BINDINGS": json.dumps([{"batteries": ["A01"], "token": "benchmark-owner"}]),
        }
        with patch.dict(os.environ, env):
            os.environ.pop("BATTERY_STAFF_ACCOUNTS", None)
            app = create_app(Path(tmp) / "bench.sqlite3", auto_tick=False)
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 20
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if not server.started:
                    raise RuntimeError("Local benchmark server did not start")
                with httpx.Client(
                    base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                    headers={"Authorization": "Bearer benchmark-owner"},
                    trust_env=False,
                    timeout=20,
                ) as client:
                    yield client
            finally:
                server.should_exit = True
                thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--font", default="C:/Windows/Fonts/msyh.ttc")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--sample-dir", type=Path, help="Save one of the measured inputs per category for manual verification"
    )
    args = parser.parse_args()
    if args.count < 1 or args.count > 60:
        parser.error("count must be between 1 and 60")
    with local_service() as client:
        report = measure(client, args.count, args.font)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.sample_dir:
        args.sample_dir.mkdir(parents=True, exist_ok=True)
        for kind, label in (("battery", "电池铭牌"), ("charger", "充电器铭牌"), ("dashboard", "仪表截图")):
            data, _, _, _ = make_sample(kind, 0, args.font)
            (args.sample_dir / f"合成-{label}.png").write_bytes(data)
    print(json.dumps(report["categories"], ensure_ascii=False))


if __name__ == "__main__":
    main()
