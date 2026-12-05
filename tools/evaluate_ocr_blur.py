"""Measure fixed photos and synthetic labels before/after deterministic optical degradations."""

import argparse
import hashlib
import io
import json
import re
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFilter, ImageOps

from evaluate_owner_ocr import local_service, make_sample, run
from battery_demo.label_ocr import extract_fields

ROOT = Path(__file__).resolve().parents[1]
LEVELS = {"control": None, "mild": 1.0, "medium": 2.5, "heavy": 6.0, "motion": 13}


def fixed_inputs(font):
    for kind in ("battery", "charger", "dashboard"):
        data, _, _, expected = make_sample(kind, 0, font)
        fields = [
            {"key": k, "value": v["value"], "unit": v["unit"], "box_px": v["bounds"]}
            for k, v in expected.items()
        ]
        yield "synthetic-" + kind, "synthetic-" + kind, data, fields, {"source": "本项目合成标准样例，索引 0"}
    devpath = ROOT / "data/ocr/public"
    public = json.loads((devpath / "manifest.json").read_text(encoding="utf-8"))["images"]
    gauge = next(row for row in public if row["file"] == "screen-youbike.jpg")
    photo_dir = ROOT / "data/ocr/field-examples"
    examples = json.loads((photo_dir / "manifest.json").read_text(encoding="utf-8"))["images"]
    for row, folder in [(gauge, devpath), *((row, photo_dir) for row in examples)]:
        data = (folder / row["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise RuntimeError("Changed source photo: " + row["file"])
        if row is gauge:
            fields = [{"key": "display_percent", "value": "95", "unit": "%", "box_px": [574, 471, 683, 519]}]
            group = "youbike-dashboard"
        else:
            fields = row["fields"]
            group = "other-charger"
        source = {
            k: row[k]
            for k in ("title", "author", "license", "license_url", "source", "object_group", "sha256")
        }
        yield Path(row["file"]).stem, group, data, fields, source


def variants(data):
    with Image.open(io.BytesIO(data)) as im:
        up = ImageOps.exif_transpose(im).convert("RGB")
    # Fixed source resolution for every blur level, no interpolation and no additional JPEG losses.
    for level, strength in LEVELS.items():
        if level == "control":
            edited = up
        elif level == "motion":
            kernel = np.zeros((strength, strength), np.float32)
            kernel[strength // 2, :] = 1 / strength
            edited = Image.fromarray(
                cv2.filter2D(np.asarray(up), -1, kernel, borderType=cv2.BORDER_REPLICATE)
            )
        else:
            edited = up.filter(ImageFilter.GaussianBlur(radius=strength))
        stream = io.BytesIO()
        edited.save(stream, "PNG", compress_level=4)
        yield level, stream.getvalue(), up.size


def numbers(value):
    if isinstance(value, list):
        return [float(number) for number in value]
    return [float(n) for n in re.findall(r"\d+(?:\.\d+)?", str(value))]


def overlaps(a, b):
    left, top, right, bottom = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if right <= left or bottom <= top:
        return False
    area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return (right - left) * (bottom - top) / max(1, area) >= 0.35


def matching(expected, field):
    if field["unit"] != expected.get("unit", "") or not overlaps(expected["box_px"], field["box"]):
        return False
    if field["key"] in ("model", "fault_code"):
        return str(expected["value"]).upper() == field["value"].upper()
    if numbers(expected["value"]) != numbers(field["value"]):
        return False
    # Conditional currents/voltages from distinct operating modes must keep their explicit condition.
    condition = expected.get("qualifier", "").upper()
    text = field["text"].upper().replace(" ", "")
    if condition.startswith("AT "):
        return condition.removeprefix("AT ").replace(" ", "") in text
    if re.search(r"\bAAA?\b", condition):
        return bool(re.search(r"(?<!A)AAA(?!A)" if "AAA" in condition else r"(?<!A)AA(?!A)", text))
    return True


def grade(expected, fields):
    pending = list(enumerate(expected))
    counts = {"target": len(expected), "correct": 0, "wrong": 0, "refused": 0, "extra": 0}
    events = []
    remaining = []
    for field in fields:
        hit = next(
            (
                entry
                for entry in pending
                if entry[1]["key"] == field.get("base_key", field["key"]) and matching(entry[1], field)
            ),
            None,
        )
        if hit is None:
            remaining.append(field)
            continue
        counts["correct"] += 1
        pending.remove(hit)
        events.append({"result": "correct", "expected": hit[1], "reading": field})
    for field in remaining:
        same_key = [entry for entry in pending if entry[1]["key"] == field.get("base_key", field["key"])]
        if not same_key:
            counts["extra"] += 1
            events.append({"result": "extra", "reading": field})
            continue
        hit = next((entry for entry in same_key if overlaps(entry[1]["box_px"], field["box"])), same_key[0])
        counts["wrong"] += 1
        pending.remove(hit)
        events.append({"result": "wrong", "expected": hit[1], "reading": field})
    for _, target in pending:
        counts["refused"] += 1
        events.append({"result": "refused", "expected": target})
    return counts, events


def evaluate(out, font):
    out.mkdir(parents=True, exist_ok=True)
    samples = out / "可选样图"
    samples.mkdir(exist_ok=True)
    rows, sources, attribution = [], {}, []
    grouped = defaultdict(dict)
    with local_service() as client:
        for name, group, data, expected, origin in fixed_inputs(font):
            sources[name] = {
                **origin,
                "source_sha256": hashlib.sha256(data).hexdigest(),
                "expected": expected,
            }
            for level, variant, size in variants(data):
                receipt = run(client, f"{name}-{level}", variant, "image/png", "test.png", include_lines=True)
                if receipt["status"] not in ("ready", "unreadable"):
                    raise RuntimeError("OCR did not complete for " + name + " " + level)
                counts, decisions = grade(expected, receipt["fields"])
                before_filter, _ = grade(expected, extract_fields(receipt["lines"]))
                rows.append(
                    {
                        "name": name,
                        "level": level,
                        "size": size,
                        "sha256": hashlib.sha256(variant).hexdigest(),
                        "counts": counts,
                        "before_directional_filter": before_filter,
                        "decisions": decisions,
                        "receipt": receipt,
                    }
                )
                sums = grouped[group].setdefault(level, {"images": 0, **dict.fromkeys(counts, 0)})
                sums["images"] += 1
                for key, count in counts.items():
                    sums[key] += count
                # Keep a small, attributed set of deterministic controls for manual upload from the UI.
                if (name, level) in {
                    ("synthetic-battery", "medium"),
                    ("synthetic-dashboard", "heavy"),
                    ("screen-youbike", "mild"),
                    ("screen-youbike", "medium"),
                    ("canon-cb-2lh", "motion"),
                    ("seven-life-aa-aaa", "mild"),
                }:
                    filename = f"{name}-{level}.png"
                    (samples / filename).write_bytes(variant)
                    attribution.append(
                        {
                            "file": filename,
                            "level": level,
                            "source_id": name,
                            **origin,
                            "modification": f"方向校正、RGB PNG。强度为 {level}（见报告参数），未缩放。",
                        }
                    )
        # Independent descriptive run on every licensed e-bike development photo. No independent accuracy claim.
        repo = ROOT / "data/ocr/public"
        public = []
        for entry in json.loads((repo / "manifest.json").read_text(encoding="utf-8"))["images"]:
            src = (repo / entry["file"]).read_bytes()
            if hashlib.sha256(src).hexdigest() != entry["sha256"]:
                raise RuntimeError("Development photo hash changed")
            result = run(
                client,
                "original-" + Path(entry["file"]).stem,
                src,
                "image/jpeg",
                entry["file"],
                include_lines=True,
            )
            public.append(
                {
                    "file": entry["file"],
                    "group": entry["object_group"],
                    "split": "development",
                    "source": entry["source"],
                    "sha256": entry["sha256"],
                    **result,
                }
            )
    report = {
        "usage": "原图自然状态（含光照、字号、视角差异）与同图人工降质配对。样本作开发与边界回归，不属于独立留出。",
        "transform": {
            "scale": 1,
            "format": "校正方向后同尺寸 RGB 无损 PNG，控制组不施加模糊",
            "GaussianBlur_radius_px": dict(list(LEVELS.items())[1:4]),
            "motion": "水平 13 像素均值核，边界复制，未加噪声",
        },
        "scoring": "预标关键字段逐个按键、值、单位和区域配对，条件电流/电压核对原文条件。target=correct+wrong+refused；extra 为多报。多个预计条件独立计数。",
        "sources": sources,
        "by_group": dict(grouped),
        "records": rows,
        "licensed_development_originals": public,
        "samples": attribution,
    }
    (samples / "来源与许可.json").write_text(
        json.dumps(attribution, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "模糊对照.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(grouped, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--font", default="C:/Windows/Fonts/msyh.ttc")
    arguments = parser.parse_args()
    evaluate(arguments.output_dir, arguments.font)
